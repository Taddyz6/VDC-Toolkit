"""Offline frame-aligned evaluation against independent human annotations."""

import re
from contextlib import ExitStack
from fractions import Fraction
from itertools import zip_longest
from pathlib import Path

from ..files import parse_json
from .geometry import covered as covers
from .geometry import iou, union_area

_SMALL_EDGE = {"face": 32, "plate": 16}
_IOU = 0.5


def _frame_id(row: dict) -> tuple[str, int]:
    asset, frame = row.get("asset_id"), row.get("frame")
    if not isinstance(asset, str) or not asset.strip() or type(frame) is not int or frame < 0:
        raise ValueError("素材编号或帧号无效。")
    return asset, frame


def _geometry(row, truth):
    width, height, digest = (row.get(k) for k in ("width", "height", "source_sha256"))
    if not all(type(v) is int and v > 0 for v in (width, height)):
        raise ValueError("覆盖记录中的图像尺寸无效。")
    if (
        not isinstance(digest, str)
        or not re.fullmatch("[0-9a-f]{64}", digest)
        or digest != truth.get("source_sha256")
    ):
        raise ValueError("真值与覆盖记录必须包含一致的源文件 SHA-256。")
    fps = row.get("fps")
    if fps is not None:
        if not isinstance(fps, str) or not re.fullmatch(
            r"[1-9][0-9]{0,9}(?:/[1-9][0-9]{0,9})?", fps
        ):
            raise ValueError("覆盖记录中的帧率须为正整数或正分数字符串。")
        fps = Fraction(fps)
    return width, height, digest, fps


def _boxes(row, field, width, height):
    boxes = row.get(field)
    if not isinstance(boxes, list):
        raise ValueError(f"每帧须提供 {field} 数组，无目标也须提供空数组。")  # noqa: TRY004 - malformed input file
    seen = set()
    for item in boxes:
        manual = field == "masks" and isinstance(item, dict) and item.get("origin") == "manual"
        allowed = ("face", "plate", "text", "other") if manual else ("face", "plate")
        if not isinstance(item, dict) or item.get("kind") not in allowed:
            raise ValueError("目标或遮盖框的类别无效。")
        box = item.get("box")
        if not isinstance(box, list) or len(box) != 4 or any(type(i) is not int for i in box):
            raise ValueError("目标框必须包含四个整数。")
        x, y, r, b = box
        if not (0 <= x < r <= width and 0 <= y < b <= height):
            raise ValueError("目标框为空或超出原图边界。")
        if field == "objects":
            track = item.get("track_id")
            if not isinstance(track, str) or not track.strip() or (item["kind"], track) in seen:
                raise ValueError("真值轨迹编号须为非空字符串，每帧同类目标不得重号。")
            seen.add((item["kind"], track))
        elif field == "detections":
            score = item.get("score")
            if (
                item.get("origin") != "model"
                or type(score) not in (int, float)
                or not 0 <= score <= 1
            ):
                raise ValueError("检测记录须包含模型来源和有效置信度。")
        elif item.get("origin") not in ("model", "gap", "manual"):
            raise ValueError("遮盖记录缺少有效来源。")
    return boxes


def _matches(objects, detections):
    remaining = dict(enumerate(objects))
    for item in sorted(detections, key=lambda d: -d["score"]):
        if not remaining:
            break
        scores = {i: iou(o["box"], item["box"]) for i, o in remaining.items()}
        best = max(scores, key=scores.get)
        if scores[best] >= _IOU:
            del remaining[best]
    return set(range(len(objects))) - remaining.keys()


def _counts():
    return {"targets": 0, "matched": 0, "fully_masked": 0}


def _score_frame(stats, objects, detections, masks, previous, tracks, fps, misses):
    streaks = {}
    for kind, group in stats.items():
        targets = [o for o in objects if o["kind"] == kind]
        predictions = [d for d in detections if d["kind"] == kind]
        local = [m for m in masks if m["kind"] == kind]
        actual = [m["box"] for m in local]
        expected = [t["box"] for t in targets]
        pixels = union_area(actual)
        combined = union_area(actual + expected)
        # Use same-kind masks only. Other classes can incidentally cover a target.
        group["mask_pixels"] += pixels
        group["outside_target_pixels"] += combined - union_area(expected)
        group["uncovered_target_pixels"] += combined - pixels
        group["same_kind_masked"] += sum(covers(b, local) for b in expected)
        group["detections"] += len(predictions)
        matched = _matches(targets, predictions)
        for i, obj in enumerate(targets):
            key = (kind, obj["track_id"])
            if key not in tracks:
                tracks[key] = False
                group["tracks"] += 1
                group["never_detected_tracks"] += 1
            if i in matched and not tracks[key]:
                tracks[key] = True
                group["never_detected_tracks"] -= 1
            box = obj["box"]
            covered = covers(box, masks)
            if not covered:
                misses.append({"kind": kind, "box": box})
            if covered:
                group["matched_and_masked" if i in matched else "covered_without_match"] += 1
                if covers(box, [m for m in masks if m["origin"] == "model"]):
                    group["model_only_masked"] += 1
                elif covers(box, [m for m in masks if m["origin"] != "manual"]):
                    group["gap_gain"] += 1
                else:
                    group["manual_gain"] += 1
            run = 0 if covered else previous.get(key, 0) + 1
            if run:
                streaks[key] = run
                group["longest_unmasked_run"] = max(group["longest_unmasked_run"], run)
            if fps is not None:
                # A shorter run at a lower frame rate can last longer.
                group["longest_unmasked_seconds"] = max(
                    group["longest_unmasked_seconds"] or 0.0, float(run / fps)
                )
            buckets = [group]
            if min(box[2] - box[0], box[3] - box[1]) < _SMALL_EDGE[kind]:
                buckets.append(group["small"])
            for bucket in buckets:
                bucket["targets"] += 1
                bucket["matched"] += int(i in matched)
                bucket["fully_masked"] += int(covered)
    return streaks


def evaluate(folder: Path, truth: Path, *, on_miss=None, on_frame=None) -> dict:
    """Read all four JSONL files in coverage order. Return aggregate metrics only."""
    paths = [folder / f"{name}.jsonl" for name in ("coverage", "findings", "actions")] + [truth]
    stats = {
        kind: {
            **_counts(),
            "detections": 0,
            "matched_and_masked": 0,
            "covered_without_match": 0,
            "model_only_masked": 0,
            "same_kind_masked": 0,
            "mask_pixels": 0,
            "outside_target_pixels": 0,
            "uncovered_target_pixels": 0,
            "gap_gain": 0,
            "manual_gain": 0,
            "tracks": 0,
            "never_detected_tracks": 0,
            "longest_unmasked_run": 0,
            "longest_unmasked_seconds": None,
            "small": _counts(),
        }
        for kind in _SMALL_EDGE
    }
    seen, current, frames, frames_with_fps = set(), None, 0, 0
    empty = masked_empty = total_pixels = 0
    with ExitStack() as stack:
        if any(p.is_symlink() or not p.is_file() for p in paths):
            raise ValueError("请提供完整的本地影像记录和真值文件，不能使用符号链接。")
        files = [stack.enter_context(p.open("rb")) for p in paths]
        for lines in zip_longest(*files):
            if None in lines:
                raise ValueError("真值、覆盖、检测和遮盖记录的帧数不一致。")
            coverage, findings, actions, labels = map(parse_json, lines)
            asset, frame = _frame_id(coverage)
            if any(_frame_id(r) != (asset, frame) for r in (findings, actions, labels)):
                raise ValueError("四份记录须按相同素材和帧号顺序逐帧对齐。")
            geometry = _geometry(coverage, labels)
            if asset != current:
                if asset in seen:
                    raise ValueError("同一素材的帧须连续排列。")
                seen.add(asset)
                current, expected, source = asset, 0, geometry
                previous, tracks = {}, {}
            if geometry != source or frame != expected:
                raise ValueError("每份素材须从第零帧连续编号，尺寸、帧率和源文件摘要须保持一致。")
            width, height, _, fps = geometry
            total_pixels += width * height
            objects = _boxes(labels, "objects", width, height)
            masks = _boxes(actions, "masks", width, height)
            if not objects:
                empty += 1
                masked_empty += int(any(m["kind"] in _SMALL_EDGE for m in masks))
            misses = []
            previous = _score_frame(
                stats,
                objects,
                _boxes(findings, "detections", width, height),
                masks,
                previous,
                tracks,
                fps,
                misses,
            )
            if on_frame is not None:
                on_frame(frames, frame, width, height, objects, masks, misses)
            if on_miss is not None and misses:
                on_miss(asset, frame, misses)
            frames_with_fps += int(fps is not None)
            expected += 1
            frames += 1
    if not frames:
        raise ValueError("评测至少需要一帧。")
    for group in stats.values():
        group["outside_target_rate"] = group["outside_target_pixels"] / total_pixels
        group["unmatched_detections"] = group["detections"] - group["matched"]
        group["unmatched_per_1000_frames"] = 1000 * group["unmatched_detections"] / frames
        for bucket in (group, group["small"]):
            total = bucket["targets"]
            bucket["recall"] = bucket["matched"] / total if total else None
            bucket["complete_mask_rate"] = bucket["fully_masked"] / total if total else None
    return {
        "assets": len(seen),
        "frames": frames,
        "total_pixels": total_pixels,
        "empty_frames": empty,
        "masked_empty_frames": masked_empty,
        "frames_with_fps": frames_with_fps,
        "iou_threshold": _IOU,
        "small_short_edge_lt_px": _SMALL_EDGE.copy(),
        "classes": stats,
    }
